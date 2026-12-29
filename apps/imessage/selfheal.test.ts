import { expect, test } from "bun:test";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { bridgeNatives, hasNative, loadState, markHealthy, natives, nativesDir, onCheck, onDeployFailed, onDeployOk, onStart, Turns } from "./selfheal.ts";

// Bun itself in omp's place: a compiled program that prints a version but unpacks no natives, so every start fails its natives check.
const withHome = async (run: (env: Record<string, string>, dir: string) => Promise<void>) => {
  const dir = mkdtempSync(join(process.env.TMPDIR || "/tmp", "selfheal-"));
  symlinkSync(process.execPath, `${dir}/omp`);
  const env = { PATH: process.env.PATH ?? "", HOME: dir, TMPDIR: dir, STATE_DIRECTORY: `${dir}/state`, FM_IMESSAGE_OMP: `${dir}/omp`,
    FM_IMESSAGE_PORT: "1", FM_IMESSAGE_ALERT_STATUS: `${dir}/alerts.status` };
  try { await run(env, dir); } finally { rmSync(dir, { recursive: true, force: true }); }
};

test("the owner is alerted once, on the second failed heal in a row", () => withHome(async (env, dir) => {
  await expect(onStart(env)).rejects.toThrow();
  expect(existsSync(`${dir}/alerts.status`)).toBe(false);
  await expect(onStart(env)).rejects.toThrow();
  await expect(onStart(env)).rejects.toThrow();
  const lines = readFileSync(`${dir}/alerts.status`, "utf8").trim().split("\n");
  expect(lines).toHaveLength(1);
  expect(lines[0]).toMatch(/^failed \[at=\d+\]: iMessage self-heal failed 2 times/);
}));

test("the alert ignores removed FM_IMESSAGE_SEND and writes the status line at once while the bridge refuses connections", () => withHome(async (env, dir) => {
  const down = { ...env, FM_IMESSAGE_SEND: `${import.meta.dir}/fm-imessage` };
  const started = Date.now();
  await expect(onStart(down)).rejects.toThrow();
  await expect(onStart(down)).rejects.toThrow();
  expect(Date.now() - started).toBeLessThan(10_000);
  expect(readFileSync(`${dir}/alerts.status`, "utf8")).toMatch(/^failed \[at=\d+\]: iMessage self-heal failed 2 times/);
}));

test("a healthy beat clears the failure count so the next failure alerts again", () => withHome(async (env, dir) => {
  await expect(onStart(env)).rejects.toThrow();
  markHealthy(env);
  expect(loadState(env)).toEqual({ pending: false, fails: 0, alerted: false, deployAlerted: false, checkAlerted: false });
  await expect(onStart(env)).rejects.toThrow();
  expect(existsSync(`${dir}/alerts.status`)).toBe(false);
}));

test("the oldest running turn sets the stuck age and a finished turn leaves it", () => {
  const turns = new Turns();
  expect(turns.oldestMs()).toBe(0);
  const first = turns.begin();
  const second = turns.begin();
  expect(turns.oldestMs(Date.now() + 5000)).toBeGreaterThanOrEqual(5000);
  first();
  second();
  expect(turns.oldestMs()).toBe(0);
});

test("a healthy bridge gets no alert and its failure count is cleared", () => withHome(async (env, dir) => {
  const server = Bun.serve({ hostname: "127.0.0.1", port: 0, fetch: () => new Response("ok\n") });
  try {
    const live = { ...env, FM_IMESSAGE_PORT: String(server.port) };
    await expect(onStart(live)).rejects.toThrow();
    await expect(onStart(live)).rejects.toThrow();
    expect(existsSync(`${dir}/alerts.status`)).toBe(false);
    expect(loadState(live).fails).toBe(0);
  } finally { server.stop(true); }
}));

// omp as the bun install and the Nix package lay it out: a script with its own @oh-my-pi packages beside it, and no ~/.omp/natives.
// Its pi-natives throws on import until native/a.node exists; the platform package holds a.node.
const withInstall = async (platformHasNode: boolean, run: (env: Record<string, string>, native: string) => Promise<void>) => {
  const dir = mkdtempSync(join(process.env.TMPDIR || "/tmp", "selfheal-bridge-"));
  const pkg = `${dir}/node_modules/@oh-my-pi/pi-natives`;
  const platform = `${dir}/node_modules/@oh-my-pi/pi-natives-${process.platform}-${process.arch}`;
  mkdirSync(`${pkg}/native`, { recursive: true });
  mkdirSync(platform, { recursive: true });
  writeFileSync(`${pkg}/package.json`, JSON.stringify({ name: "@oh-my-pi/pi-natives", type: "module", main: "./native/index.js" }));
  writeFileSync(`${pkg}/native/index.js`, `import { accessSync } from "node:fs";\naccessSync(new URL("./a.node", import.meta.url));\n`);
  if (platformHasNode) writeFileSync(`${platform}/a.node`, "x");
  writeFileSync(`${dir}/omp`, "#!/bin/sh\necho omp/19.5.1\n");
  chmodSync(`${dir}/omp`, 0o755);
  const env = { PATH: process.env.PATH ?? "", HOME: dir, TMPDIR: dir, STATE_DIRECTORY: `${dir}/state`, FM_IMESSAGE_OMP: `${dir}/omp` };
  try { await run(env, `${pkg}/native`); } finally { rmSync(dir, { recursive: true, force: true }); }
};

// #1853: only a compiled omp unpacks its natives into ~/.omp/natives; an omp built from npm packages loads its own.
test("a compiled omp whose natives do not unpack into ~/.omp/natives fails the natives check", () => withHome(async (env) => {
  await expect(natives(env)).rejects.toThrow(/did not unpack natives that load/);
}));

test("an omp built from npm packages passes the start check, though it never writes ~/.omp/natives", () => withInstall(true, async (env, native) => {
  writeFileSync(`${native}/a.node`, "x");
  await onStart(env);
  expect(loadState(env)).toEqual({ pending: true, fails: 0, alerted: false, deployAlerted: false, checkAlerted: false });
}));

test("a pi-natives install with its .node missing is repaired from the platform package and then loads", () => withInstall(true, async (env, native) => {
  expect(existsSync(`${native}/a.node`)).toBe(false);
  expect(await bridgeNatives(env)).toBe("repaired");
  expect(existsSync(`${native}/a.node`)).toBe(true);
  expect(await bridgeNatives(env)).toBe("ok");
}));

test("a pi-natives install that cannot be repaired fails, so the start exits non-zero", () => withInstall(false, async (env) => {
  await expect(bridgeNatives(env)).rejects.toThrow(/no \.node to copy/);
}));

test("natives are found in a single embedded-* folder when the version folder has no .node", () => {
  const dir = mkdtempSync(join(tmpdir(), "natives-"));
  try {
    expect(nativesDir(dir)).toBe(dir);
    mkdirSync(`${dir}/embedded-abc`);
    expect(nativesDir(dir)).toBe(`${dir}/embedded-abc`);
    writeFileSync(`${dir}/a.node`, "");
    expect(nativesDir(dir)).toBe(dir);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("with several embedded-* folders the newest one is used", () => {
  const dir = mkdtempSync(join(tmpdir(), "natives-"));
  try {
    mkdirSync(`${dir}/embedded-old`);
    mkdirSync(`${dir}/embedded-new`);
    utimesSync(`${dir}/embedded-old`, 1000, 1000);
    utimesSync(`${dir}/embedded-new`, 2000, 2000);
    expect(nativesDir(dir)).toBe(`${dir}/embedded-new`);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("the natives check accepts the one unsuffixed .node of omp 19.4 and the build that fits the CPU, and nothing else", () => {
  expect(hasNative(["pi_natives.linux-x64.node"], true)).toBe(true);
  expect(hasNative(["pi_natives.linux-x64.node"], false)).toBe(true);
  expect(hasNative(["pi_natives.linux-x64-modern.node"], true)).toBe(true);
  expect(hasNative(["pi_natives.linux-x64-baseline.node"], true)).toBe(false);
  expect(hasNative([], true)).toBe(false);
});

test("deploy outage alerts once per outage and clears after deploy-ok", () => withHome(async (env, dir) => {
  expect(await onDeployFailed(env, "PHOTON_PROJECT_ID and PHOTON_PROJECT_SECRET are not set")).toBe("status");
  expect(await onDeployFailed(env, "PHOTON_PROJECT_ID and PHOTON_PROJECT_SECRET are not set")).toBe("suppressed");
  const lines = readFileSync(`${dir}/alerts.status`, "utf8").trim().split("\n");
  expect(lines).toHaveLength(1);
  expect(lines[0]).toContain("iMessage deploy stopped: PHOTON_PROJECT_ID and PHOTON_PROJECT_SECRET are not set");
  // Healthy heartbeat must not clear deployAlerted.
  markHealthy(env);
  expect(loadState(env).deployAlerted).toBe(true);
  expect(await onDeployFailed(env, "PHOTON_PROJECT_ID and PHOTON_PROJECT_SECRET are not set")).toBe("suppressed");
  onDeployOk(env);
  expect(loadState(env).deployAlerted).toBe(false);
  expect(await onDeployFailed(env, "imessage-deploy.ts failed with exit code 1")).toBe("status");
  expect(readFileSync(`${dir}/alerts.status`, "utf8").trim().split("\n")).toHaveLength(2);
}));

test("periodic bridge check alerts once on missing slot or disconnected transport and resets when connected", () => withHome(async (env, dir) => {
  expect(await onCheck(env)).toBe("status");
  expect(await onCheck(env)).toBe("suppressed");
  // A deploy failure during the same outage must not send a second alert.
  expect(await onDeployFailed(env, "missing creds")).toBe("suppressed");
  let lines = readFileSync(`${dir}/alerts.status`, "utf8").trim().split("\n");
  expect(lines).toHaveLength(1);
  expect(lines[0]).toContain("no active slot is deployed");

  mkdirSync(env.STATE_DIRECTORY, { recursive: true });
  writeFileSync(`${env.STATE_DIRECTORY}/active`, "blue\n");
  let connected = false;
  let sawTransportQuery = false;
  const server = Bun.serve({
    hostname: "127.0.0.1",
    port: 0,
    fetch: (req) => {
      if (new URL(req.url).searchParams.get("transport") === "1") sawTransportQuery = true;
      return Response.json({ ok: connected, transports: { photon: { connected } } }, { status: connected ? 200 : 503 });
    },
  });
  try {
    const live = { ...env, FM_IMESSAGE_PORT: String(server.port) };
    // Disconnected transport while bridge HTTP answers must not clear the outage.
    expect(await onCheck(live)).toBe("suppressed");
    expect(sawTransportQuery).toBe(true);
    expect(loadState(live).alerted).toBe(true);
    connected = true;
    expect(await onCheck(live)).toBe("ok");
    expect(loadState(live).checkAlerted).toBe(false);
    expect(loadState(live).alerted).toBe(false);
    // deployAlerted stays set until deploy-ok runs, but must not silence a new bridge outage.
    expect(loadState(live).deployAlerted).toBe(true);
    connected = false;
    expect(await onCheck(live)).toBe("status");
    lines = readFileSync(`${dir}/alerts.status`, "utf8").trim().split("\n");
    expect(lines).toHaveLength(2);
    expect(lines[1]).toContain("transport health answered 503");
  } finally { server.stop(true); }
}));

test("out-of-band relay command receives outage alerts without calling fm-imessage and falls back on failure", () => withHome(async (env, dir) => {
  const relayLog = `${dir}/relay.log`;
  const okRelay = `${dir}/relay-ok`;
  writeFileSync(okRelay, `#!/bin/sh\nprintf '%s\\n' "$*" > ${JSON.stringify(relayLog)}\n`);
  chmodSync(okRelay, 0o755);
  expect(await onDeployFailed({ ...env, FM_IMESSAGE_ALERT_RELAY_CMD: okRelay }, "missing creds")).toBe("relay");
  expect(existsSync(`${dir}/alerts.status`)).toBe(false);
  expect(readFileSync(relayLog, "utf8").trim()).toBe("-- iMessage deploy stopped: missing creds");

  expect(await onDeployFailed({ ...env, FM_IMESSAGE_ALERT_RELAY_CMD: okRelay }, "missing creds")).toBe("suppressed");
  markHealthy(env);
  onDeployOk(env);
  const badRelay = `${dir}/relay-fail`;
  writeFileSync(badRelay, "#!/bin/sh\necho 'relay stdout'\necho 'ssh target rejected' >&2\nexit 1\n");
  chmodSync(badRelay, 0o755);
  const result = Bun.spawnSync([process.execPath, `${import.meta.dir}/selfheal.ts`, "deploy-failed", "deploy exit 1"], {
    env: { ...env, FM_IMESSAGE_ALERT_RELAY_CMD: badRelay },
  });
  expect(result.exitCode).toBe(0);
  expect(result.stderr.toString()).toContain("ssh target rejected");
  expect(result.stderr.toString()).not.toContain("relay stdout");
  expect(readFileSync(`${dir}/alerts.status`, "utf8")).toContain("iMessage deploy stopped: deploy exit 1");
}));

// Bounded check over event sequences (length <= 3) on real selfheal.ts functions:
// 1. At most one bridge-down alert fires per outage across deploy-failed, check-down, and onStart.
// 2. markHealthy and check-up never clear deployAlerted; only deploy-ok clears deployAlerted.
test("bounded check: alert deduplication and deployAlerted ownership hold for all event sequences up to length 3", () => withHome(async (env, dir) => {
  type Ev = "deploy-failed" | "deploy-ok" | "check-down" | "check-up" | "mark-healthy" | "start-fail";
  const events: Ev[] = ["deploy-failed", "deploy-ok", "check-down", "check-up", "mark-healthy", "start-fail"];
  const server = Bun.serve({
    hostname: "127.0.0.1",
    port: 0,
    fetch: () => Response.json({ ok: true, transports: { photon: { connected: true } } }),
  });
  try {
    mkdirSync(env.STATE_DIRECTORY, { recursive: true });
    writeFileSync(`${env.STATE_DIRECTORY}/active`, "blue\n");
    const countAlerts = () => existsSync(`${dir}/alerts.status`)
      ? readFileSync(`${dir}/alerts.status`, "utf8").trim().split("\n").filter(Boolean).length
      : 0;
    const step = async (ev: Ev) => {
      const beforeAlerts = countAlerts();
      const beforeState = loadState(env);
      if (ev === "deploy-failed") await onDeployFailed(env, "missing creds");
      else if (ev === "deploy-ok") onDeployOk(env);
      else if (ev === "check-down") await onCheck({ ...env, FM_IMESSAGE_PORT: "1" });
      else if (ev === "check-up") await onCheck({ ...env, FM_IMESSAGE_PORT: String(server.port) });
      else if (ev === "mark-healthy") markHealthy(env);
      else if (ev === "start-fail") await onStart(env).catch(() => {});
      const afterAlerts = countAlerts();
      const afterState = loadState(env);
      const sent = afterAlerts - beforeAlerts;
      if (ev === "check-down") {
        expect(sent).toBe(beforeState.alerted || beforeState.checkAlerted ? 0 : 1);
      }
      if (ev === "deploy-failed" && (beforeState.alerted || beforeState.deployAlerted)) {
        expect(sent).toBe(0);
      }
      if ((ev === "mark-healthy" || ev === "check-up") && beforeState.deployAlerted) {
        expect(afterState.deployAlerted).toBe(true);
      }
      if (ev === "start-fail" && beforeState.deployAlerted) {
        expect(afterState.deployAlerted).toBe(true);
      }
      expect(sent).toBeLessThanOrEqual(1);
    };
    const sequences: Ev[][] = [];
    for (const a of events) {
      for (const b of events) {
        for (const c of events) {
          sequences.push([a, b, c]);
        }
      }
    }
    for (const seq of sequences) {
      rmSync(`${dir}/alerts.status`, { force: true });
      rmSync(`${env.STATE_DIRECTORY}/selfheal.json`, { force: true });
      for (const ev of seq) await step(ev);
    }
  } finally { server.stop(true); }
}));
